"""The ROS half of the dashboard backend.

It reads. Callbacks only put the newest message aside (nothing is encoded, nothing is written in a callback);
frames are built from those messages by the web half, in worker threads, and only for streams a browser
asked for. The large inputs (pictures, the terrain grid, the map, the global costmap, the 3D map) are
subscribed to only while a browser wants them.

The rover perceives with its depth camera only (the lidar was taken off on 2026-12-10): the terrain and its
obstacles come from rover_depth_camera, the map, the odometry and the 3D map from RTAB-Map, the costmaps
from Nav2's costmap nodes. The topics are parameters; a part that does not run is shown as not there.

It writes, each time only on an accepted request or on the rover's own side: its own parameters, the
whitelisted parameters of other nodes (through their parameter service), the drive (cmd_vel and teensy/arm,
see drive.py: only while a browser drives from the TRAVERSAL or ABEX page, never in AUTONOMOUS), the ABEx
records on the rover's disk (science.py) and the CAMERA page's recordings and photos (cameras.py). It never
publishes on a sensor or perception topic; its other publisher is /diagnostics.
"""
import concurrent.futures
import math
import os
import queue
import time

import numpy as np
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from geometry_msgs.msg import Twist
from nav_msgs.msg import OccupancyGrid, Odometry, Path
from rcl_interfaces.msg import Parameter as ParameterMsg
from rcl_interfaces.msg import ParameterType, ParameterValue
from rcl_interfaces.srv import GetParameters, SetParameters
from rclpy.clock import Clock, ClockType
from rclpy.duration import Duration
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from rclpy.time import Time
from sensor_msgs.msg import CameraInfo, CompressedImage, FluidPressure, Illuminance, Image, JointState
from sensor_msgs.msg import NavSatFix, PointCloud2, Range, RelativeHumidity, Temperature
from std_msgs.msg import Bool, Float32, Float64, String
from tf2_ros import Buffer, TransformException, TransformListener
from vision_msgs.msg import Detection2DArray, Detection3DArray

from rover_dashboard import cameras, command_gate, depth_picture, drive, encoders, gps, health, manipulator
from rover_dashboard import params, protocol, science, streams, system_stats
from rover_interfaces.msg import MissionMode, MissionObjectArray, ObstacleArray

NEWEST = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
KEPT = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=1, reliability=ReliabilityPolicy.RELIABLE,
                  durability=DurabilityPolicy.TRANSIENT_LOCAL)
IDLE_S = 3.0                    # a large input is given up this long after the last browser stopped wanting it
UNHEARD_S = 10.0                # other nodes report every second: nothing from any of them for this long is a fault
OWN_REPORT = 'rover_dashboard: backend of the dashboard'
MODE_OF = {MissionMode.TELEOP: 'TELEOP', MissionMode.RECON: 'RECON', MissionMode.AUTONOMOUS: 'AUTONOMOUS'}
CAMERA_INPUTS = frozenset(cameras.SOURCE.values())
LOST_COVARIANCE = 9999.0        # RTAB-Map's odometry, lost, sends a pose with this variance (publish_null_when_lost)

# key: (parameter with the topic, default topic, type, expected rate (0 = sent on change), QoS, component)
WATCHED = {
    'colour_info': ('colour_info_topic', '/camera/camera/color/camera_info', CameraInfo, 15.0, NEWEST, 'd455'),
    'depth_info': ('depth_info_topic', '/camera/camera/depth/camera_info', CameraInfo, 15.0, NEWEST, 'd455'),
    'terrain_obstacles': ('terrain_obstacles_topic', '/perception/terrain/obstacles', ObstacleArray, 10.0,
                          NEWEST, 'terrain'),
    'detections_2d': ('detections_topic', '/perception/detections_2d', Detection2DArray, 10.0, NEWEST,
                      'detection'),
    'objects_3d': ('objects_3d_topic', '/perception/objects_3d', Detection3DArray, 10.0, NEWEST, 'detection'),
    'markers': ('markers_topic', '/perception/markers', Detection3DArray, 5.0, NEWEST, 'detection'),
    'no_go_points': ('no_go_topic', '/perception/no_go_points', PointCloud2, 0.0, NEWEST, 'detection'),
    'odometry': ('odometry_topic', '/odom', Odometry, 10.0, NEWEST, 'mapping'),
    'map_path': ('map_path_topic', '/rtabmap/mapPath', Path, 0.0, NEWEST, 'mapping'),
    'local_costmap': ('local_costmap_topic', '/local_costmap/costmap', OccupancyGrid, 2.0, NEWEST, 'costmaps'),
    'object_map': ('object_map_topic', '/perception/object_map', MissionObjectArray, 1.0, KEPT, 'objects'),
}
# stream: (key, parameter with the topic, default topic, type): subscribed to while a browser wants the stream
ON_DEMAND = {
    'terrain_grid': ('terrain_grid', 'terrain_grid_topic', '/perception/terrain/grid', OccupancyGrid),
    'map_grid': ('map_grid', 'map_topic', '/map', OccupancyGrid),
    'global_costmap': ('global_costmap', 'global_costmap_topic', '/global_costmap/costmap', OccupancyGrid),
    'map_cloud': ('map_cloud', 'map_cloud_topic', '/rtabmap/cloud_map', PointCloud2),
    'detections': ('detections_image', 'detections_image_topic', '/perception/detections_image/compressed',
                   CompressedImage),
    'rgb': ('colour_image', 'colour_topic', '/camera/camera/color/image_raw', Image),
    'depth': ('depth_image', 'depth_topic', '/camera/camera/depth/image_rect_raw', Image),
    'drive_video': ('drive_image', 'drive_video_topic', '/webcam/image_raw/compressed', CompressedImage),
    'cam3': ('cam3_image', 'cam3_topic', '/cameras/cam3/image_raw/compressed', CompressedImage),
    'cam4': ('cam4_image', 'cam4_topic', '/cameras/cam4/image_raw/compressed', CompressedImage),
    'cam5': ('cam5_image', 'cam5_topic', '/cameras/cam5/image_raw/compressed', CompressedImage),
    'cam6': ('cam6_image', 'cam6_topic', '/cameras/cam6/image_raw/compressed', CompressedImage),
}
# streams made from the input of another one: wanting them keeps that input subscribed
SHARED = {'d455_video': 'rgb', 'cloud': 'depth'}
WANTED_BY = tuple(ON_DEMAND) + tuple(SHARED)        # streams that need a large input while a browser has them on
# science channel type: (message, field that carries the number)
SCIENCE_MESSAGES = {'temperature': (Temperature, 'temperature'), 'humidity': (RelativeHumidity, 'relative_humidity'),
                    'pressure': (FluidPressure, 'fluid_pressure'), 'illuminance': (Illuminance, 'illuminance'),
                    'range': (Range, 'range'), 'float32': (Float32, 'data'), 'float64': (Float64, 'data')}
SENSOR = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=10, reliability=ReliabilityPolicy.BEST_EFFORT)
# component of the overview: the nodes whose diagnostics count for it (start of the status name)
COMPONENT_NODES = {
    'd455': (), 'terrain': ('rover_depth_camera',),
    'detection': ('rover_object_detection', 'rover_colour_markers'), 'mapping': ('rtabmap', 'rgbd_odometry'),
    'costmaps': ('local_costmap', 'global_costmap'), 'objects': ('rover_object_map',),
}
# inputs subscribed to only on demand that count for a component all the same: by their publishers
PRESENT_FOR = {'map_grid': 'mapping', 'global_costmap': 'costmaps'}
PERCEPTION = ('terrain', 'detection', 'objects', 'mapping', 'costmaps')
# what a browser may change on other nodes: name: (parameter with the node's name, parameter, low, high, text)
REMOTE = {
    'detector.confidence': ('detector_node', 'confidence', 0.05, 0.95,
                            'Detections with a lower score are dropped.'),
    'detector.annotated_rate_hz': ('detector_node', 'annotated.rate_hz', 0.5, 10.0,
                                   'Pictures with the detections drawn in, per second.'),
}
RATES = {'status': 2.0, 'diagnostics': 1.0, 'poses': 5.0, 'objects': 2.0, 'obstacles': 5.0, 'costmap': 2.0,
         'terrain_grid': 2.0, 'photo': 2.0, 'detections': 5.0, 'rgb': 5.0, 'depth': 5.0, 'drive': 10.0,
         'drive_video': 30.0, 'gps': 1.0, 'science': 2.0, 'd455_video': 30.0, 'cam3': 30.0, 'cam4': 30.0,
         'cam5': 30.0, 'cam6': 30.0, 'cameras': 1.0, 'mapping': 2.0, 'map_grid': 0.5, 'global_costmap': 0.5,
         'map_cloud': 0.2, 'manipulator': 10.0}
ON_AT_START = ['diagnostics', 'poses', 'objects', 'obstacles', 'costmap', 'photo', 'detections', 'mapping']

FIXED = ('host', 'port', 'web_root', 'title', 'recon.root', 'audit.folder', 'detector_node', 'mode_topic',
         'base_frame', 'odom_frame', 'map_frame', 'camera_frame', 'drive.enabled', 'drive.file',
         'drive.cmd_vel_topic', 'drive.arm_topic', 'drive.status_topic', 'drive.rate_hz', 'drive.speed',
         'drive.curve', 'drive.accel', 'drive.coast', 'drive.brake', 'gps_topic', 'gps.spacing_m',
         'gps.track_points', 'science.folder', 'science.channels', 'science.panorama_frames',
         'science.stitch_width', 'cameras.folder', 'arm.enabled', 'arm.joints', 'arm.command_topic',
         'arm.state_topic', 'arm.rate_hz', 'arm.hold_s', 'arm.ramp_s', 'arm.level') \
    + tuple(entry[0] for entry in WATCHED.values()) + tuple(entry[1] for entry in ON_DEMAND.values())
TABLE = {                                                               # name: (default, lowest, highest, meaning)
    'host': ('0.0.0.0', None, None, 'Address the web server listens on. 0.0.0.0 = every network of the rover.'),
    'port': (8080, 1024, 65535, 'Port of the web server: the base station opens http://<rover-ip>:<port>.'),
    'web_root': ('', None, None, 'Folder with the built frontend. Empty = the one installed with the package.'),
    'title': ('VYOMI', None, None, 'Name shown at the top of the dashboard.'),
    'recon.root': ('~/rover_ws/recon', None, None, 'Folder the object map writes its runs to. Only read.'),
    'audit.folder': ('~/rover_ws/dashboard_audit', None, None, 'Folder of the audit trail. Empty = none.'),
    'detector_node': ('rover_object_detection', None, None, 'Name of the detector node, for its thresholds.'),
    'mode_topic': ('/mission/mode', None, None, 'Mission mode as set by the mission software, if it runs.'),
    'base_frame': ('base_link', None, None, 'Frame of the rover.'),
    'odom_frame': ('odom', None, None, 'Frame of the odometry (RTAB-Map\'s) and of the local costmap.'),
    'map_frame': ('map', None, None, 'Frame of the map (RTAB-Map\'s), the global costmap and the object map.'),
    'camera_frame': ('camera_link', None, None, 'Frame of the camera.'),
    'mode': ('TELEOP', None, None, 'Mission mode at start: TELEOP, RECON or AUTONOMOUS. Changing it here is '
                                   'the way out of AUTONOMOUS.'),
    'budget_bps': (2000000.0, 50000.0, 1000000000.0, 'What all browsers together may be sent (bits per second).'),
    'link.backlog_s': (1.5, 1.0, 10.0, 'Pictures and data wait while a frame sent more than this long ago is '
                                       'not reported as arrived by the browser (s). The browser reports '
                                       'twice a second.'),
    'streams.on_at_start': (list(ON_AT_START), None, None, 'Streams a new connection gets without asking.'),
    'jpeg.height': (480, 120, 1080, 'Height of the pictures sent (pixels); larger ones are shrunk.'),
    'jpeg.quality': (50, 10, 95, 'JPEG quality of the pictures sent.'),
    'depth.unit_m': (0.001, 1e-5, 1.0, 'Metres per count of a 16-bit depth image.'),
    'depth.speckle_px': (20, 0, 500, 'Depth picture: islands of depth smaller than this many pixels are taken '
                                     'out before the other filters (stray pixels that hang in the air); 0 = '
                                     'off. A thing smaller than this in the picture is taken out too.'),
    'depth.decimation': (2, 1, 8, 'Depth picture, Intel\'s decimation filter: every n x n block of pixels becomes '
                                  'one (median of its depths for 2 and 3, mean above); 1 = off.'),
    'depth.spatial': (True, None, None, 'Depth picture, Intel\'s spatial filter (edge-preserving smoothing) on.'),
    'depth.spatial_alpha': (0.5, 0.25, 1.0, 'Spatial filter: weight of a pixel against its smoothed neighbour; '
                                            '1 = no smoothing.'),
    'depth.spatial_delta': (20, 1, 50, 'Spatial filter: neighbours differing by this much or more are an '
                                       'edge and not smoothed (1/32 px of disparity).'),
    'depth.spatial_iterations': (2, 1, 5, 'Spatial filter: passes over the picture.'),
    'depth.temporal': (True, None, None, 'Depth picture, Intel\'s temporal filter (each pixel against the last '
                                         'picture) on.'),
    'depth.temporal_alpha': (0.4, 0.0, 1.0, 'Temporal filter: weight of the new picture; 1 = no smoothing.'),
    'depth.temporal_delta': (20, 1, 100, 'Temporal filter: a pixel that changed this much or more is shown '
                                         'as measured (1/32 px of disparity).'),
    'depth.temporal_persistence': (3, 0, 8, 'Temporal filter: when a pixel without depth takes its last one. '
                                            '0 never, 1 valid in 8 of the last 8 pictures, 2 in 2 of 3, 3 in 2 '
                                            'of 4, 4 in 2 of 8, 5 in 1 of 2, 6 in 1 of 5, 7 in 1 of 8, 8 always.'),
    'depth.hole_filling': ('nearest', None, None, 'Depth picture, Intel\'s hole filling: off, left (from the '
                                                  'pixel to the left), nearest or farthest (of the pixels above, '
                                                  'to the left and below; the SDK\'s default is farthest).'),
    'depth.scale': ('dynamic', None, None, 'Colours of the depth picture: dynamic = spread over the depths in '
                                           'view by their histogram (the RealSense Viewer\'s default); fixed = '
                                           'from depth.min_m to depth.max_m, the same colour always the same '
                                           'distance.'),
    'depth.min_m': (0.0, 0.0, 16.0, 'With depth.scale fixed: the depth of the first colour (m).'),
    'depth.max_m': (6.0, 0.0, 16.0, 'With depth.scale fixed: the depth of the last colour (m).'),
    'depth.colour_map': ('jet', None, None, 'Colour map of the depth picture, one of librealsense\'s: jet (near '
                                            'blue, far dark red), classic, white_to_black, black_to_white, bio, '
                                            'cold, warm, hue.'),
    'cloud.points': (5000, 500, 5000, 'Most points of a point cloud sent on request.'),
    'mapping.max_cells': (800, 100, 4000, 'The map and the global costmap are sent with at most this many cells a '
                                          'side: a larger one goes coarser, each cell the highest cost of the '
                                          'cells it covers (an obstacle is never lost).'),
    'mapping.cloud_points': (20000, 1000, 100000, 'Most points of the 3D map sent; a larger map is thinned evenly.'),
    'mapping.path_points': (400, 50, 5000, 'Most points of the map\'s path sent; a longer path is thinned evenly.'),
    'no_go.cell_m': (0.1, 0.02, 1.0, 'No-go points are sent as cells of this size (m).'),
    'photo.side': (320, 64, 1280, 'Longer side of the small photographs of mission objects (pixels).'),
    'export.share': (0.5, 0.05, 1.0, 'Share of the budget a download of the recon files may use.'),
    'health.warn_share': (0.8, 0.1, 1.0, 'Below this share of its expected rate a topic is in Warning.'),
    'health.stale_s': (1.0, 0.1, 60.0, 'No message for this long: Error (s).'),
    'health.lost_s': (5.0, 0.5, 600.0, 'No message for this long: Disconnected (s).'),
    'drive.enabled': (True, None, None, 'Driving from the TRAVERSAL and ABEX pages (drive.py). false = the pages '
                                        'show the Teensy\'s telemetry only.'),
    'drive.file': ('', None, None, 'drive.yaml with the rover\'s speed and turn limits. Empty = the one '
                                   'rover_control reads (rover_description\'s, else its own).'),
    'drive.cmd_vel_topic': ('/cmd_vel', None, None, 'Drive command (geometry_msgs/Twist), as rover_control.'),
    'drive.arm_topic': ('/teensy/arm', None, None, 'Arming of the Teensy (std_msgs/Bool), as rover_control.'),
    'drive.status_topic': ('/teensy/status', None, None, 'Lines of the Teensy and its bridge (std_msgs/String).'),
    'drive.rate_hz': (30.0, 5.0, 50.0, 'Drive commands per second while a browser drives.'),
    'drive.hold_s': (0.5, 0.2, 2.0, 'Dead man: the rover stops when no keys came from the driving browser for '
                                    'this long (s). Browsers repeat them 10 times a second.'),
    'drive.speed': (1.0, 0.05, 1.0, 'Top speed at the start, share of full motor speed (rover_control: speed).'),
    'drive.curve': (0.65, 0.1, 0.9, 'Share of the motor speed full steering takes at top speed (rover_control).'),
    'drive.accel': (0.6, 0.05, 5.0, 'Speeding up (m/s^2), as rover_control\'s dashboard.'),
    'drive.coast': (0.5, 0.05, 5.0, 'Rolling out with no key down (m/s^2), as rover_control\'s dashboard.'),
    'drive.brake': (1.6, 0.05, 10.0, 'Braking with the opposite key (m/s^2), as rover_control\'s dashboard.'),
    'drive_video.height': (1080, 120, 2160, 'Height of the drive camera\'s pictures sent (pixels); a taller one '
                                            'is shrunk, one that fits goes as the camera made it.'),
    'drive_video.quality': (70, 10, 95, 'JPEG quality of a drive camera picture that had to be shrunk.'),
    'gps_topic': ('/gps/fix', None, None, 'GNSS fix (sensor_msgs/NavSatFix) for the map. Only read.'),
    'gps.spacing_m': (1.0, 0.1, 50.0, 'The track keeps a point every this many metres.'),
    'gps.track_points': (600, 50, 5000, 'Most points of the track; beyond, its older half is thinned.'),
    'map.targets': ([''], None, None, 'Places for the map: "name, latitude, longitude" (WGS 84, decimal degrees), '
                                      'e.g. delivery points; an empty text is no place.'),
    'science.folder': ('~/rover_ws/abex', None, None, 'Folder of the ABEx records, one sub-folder per expedition.'),
    'science.channels': (list(science.DEFAULT_CHANNELS), None, None, 'Science kit channels: "key | label | topic '
                                                                     '| type | unit [| required]", type one of '
                                                                     + ', '.join(science.TYPES) + '.'),
    'science.panorama_interval_s': (1.0, 0.2, 5.0, 'A panorama takes a picture every this many seconds.'),
    'science.panorama_frames': (36, 3, 80, 'Most pictures of one panorama.'),
    'science.stitch_width': (1280, 480, 1920, 'Width the pictures are scaled to for stitching (pixels).'),
    'cameras.height': (1080, 120, 2160, 'CAMERA page: height of the pictures of the D455 and cameras 3 to 6 sent '
                                        '(pixels); a taller one is shrunk on the rover, one that fits goes as the '
                                        'camera made it. The drive camera\'s is drive_video.height.'),
    'cameras.quality': (80, 10, 95, 'CAMERA page: JPEG quality of a picture made or shrunk on the rover to be sent.'),
    'cameras.record_quality': (90, 50, 100, 'JPEG quality of the D455\'s raw pictures in recordings and photos '
                                            '(the other cameras\' are kept as the camera made them).'),
    'cameras.folder': ('~/rover_ws/recordings', None, None, 'Folder of the CAMERA page\'s recordings and photos.'),
    'cameras.min_free_gb': (2.0, 0.1, 10000.0, 'A recording is not started, and stops, when the disk has less than '
                                               'this left (GB).'),
    'arm.enabled': (True, None, None, 'Moving the robot arm from the ARM page (manipulator.py). false = the page '
                                      'shows it and sends nothing. It moves only when arm.joints names its joints.'),
    'arm.joints': ([''], None, None, 'The robot arm\'s joints in order, by the names its driver knows them (at '
                                     'most %d); an empty text is none. No joint = the arm is not set up: nothing '
                                     'is published.' % manipulator.MAX_JOINTS),
    'arm.command_topic': ('/arm/joint_jog', None, None, 'What the ARM page sends (sensor_msgs/JointState): name = '
                                                        'the joints, velocity = share of full speed, -1 .. 1.'),
    'arm.state_topic': ('/arm/joint_states', None, None, 'The arm\'s joint positions (sensor_msgs/JointState) for '
                                                         'the page. Only read. Empty = none.'),
    'arm.rate_hz': (20.0, 5.0, 50.0, 'Arm commands per second while a browser moves the arm.'),
    'arm.hold_s': (0.5, 0.2, 2.0, 'Dead man: the joints stop when nothing came from the browser that moves the arm '
                                  'for this long (s). It repeats what it holds 10 times a second.'),
    'arm.ramp_s': (0.3, 0.0, 3.0, 'A joint reaches the speed asked for after this long (s); it stops at once.'),
    'arm.level': (2, 1, manipulator.LEVELS, 'Speed level of the arm at the start: level n = n / %d of each '
                                            'joint\'s full speed.' % manipulator.LEVELS),
}
TABLE.update({entry[0]: (entry[1], None, None, 'Topic "%s". Only read.' % key) for key, entry in WATCHED.items()})
TABLE.update({entry[1]: (entry[2], None, None, 'Topic of the stream "%s", read while a browser wants it.' % name)
              for name, entry in ON_DEMAND.items()})
TABLE.update({'expected_hz.' + key: (entry[3], 0.0, 200.0, 'Expected rate of "%s" (Hz); 0 = sent on change.' % key)
              for key, entry in WATCHED.items()})
TABLE.update({'rate.' + name: (rate, 0.1, 30.0, 'Most frames of the stream "%s" per second.' % name)
              for name, rate in RATES.items()})
# the backend's own settings a browser may change (never in AUTONOMOUS). The rates of the CAMERA page's own
# streams are not among them (that page offers EXPAND, RECORD and PHOTO only); the drive camera's is: the
# TRAVERSAL page sets it (RATE 30 / 15 / 5)
CAMERA_PAGE_ONLY = tuple(stream for stream in cameras.STREAMS if stream != 'drive_video') + ('cameras',)
BROWSER_SETTINGS = ('budget_bps', 'jpeg.height', 'jpeg.quality', 'drive_video.height', 'drive_video.quality',
                    'cameras.height', 'depth.decimation', 'depth.speckle_px') \
    + tuple('rate.' + name for name in RATES if name not in CAMERA_PAGE_ONLY)


def check(values):
    problems = []
    if values['mode'] not in command_gate.MODES:
        problems.append('mode: "%s" is not one of %s' % (values['mode'], ', '.join(command_gate.MODES)))
    unknown = [name for name in values['streams.on_at_start'] or [] if name not in protocol.SWITCHABLE]
    if unknown:
        problems.append('streams.on_at_start: %s cannot be switched' % ', '.join(unknown))
    if values['depth.max_m'] <= values['depth.min_m']:
        problems.append('depth.max_m must be larger than depth.min_m')
    for name, allowed in (('depth.hole_filling', depth_picture.HOLE_FILLS), ('depth.scale', depth_picture.SCALES),
                          ('depth.colour_map', tuple(depth_picture.COLOUR_MAPS))):
        if values[name] not in allowed:
            problems.append('%s: "%s" is not one of %s' % (name, values[name], ', '.join(allowed)))
    for parse, name in ((science.parse_channels, 'science.channels'), (gps.parse_targets, 'map.targets'),
                        (manipulator.parse_joints, 'arm.joints')):
        try:
            parse(values[name])
        except ValueError as exc:
            problems.append(str(exc))
    return problems


def seconds(stamp):
    return stamp.sec + stamp.nanosec * 1e-9


def yaw_of(q):
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


def level_of(status):
    return status.level[0] if isinstance(status.level, (bytes, bytearray)) else int(status.level)


def r2(value):
    return protocol.clean(value, 2)


def obstacle_rows(message):
    """[x, y, z, size x, size y, size z, nearest range, bearing (deg), width, source, kind] per obstacle."""
    return [[r2(o.centroid.x), r2(o.centroid.y), r2(o.centroid.z), r2(o.extent.x), r2(o.extent.y),
             r2(o.extent.z), r2(o.min_range), protocol.clean(math.degrees(o.bearing), 1), r2(o.width),
             o.source, o.kind] for o in message.obstacles]


def closest(message):
    """The nearest obstacle of a list as {range, bearing, source, kind}, or None."""
    if not message.obstacles:
        return None
    nearest = min(message.obstacles, key=lambda o: o.min_range)
    return {'range': r2(nearest.min_range), 'bearing': protocol.clean(math.degrees(nearest.bearing), 1),
            'source': nearest.source, 'kind': nearest.kind}


def cloud_xy(message):
    """(N, 2) x and y of a PointCloud2 whose x and y are 32-bit floats. No copy, no loop."""
    offsets = {f.name: f.offset for f in message.fields if f.datatype == 7 and f.name in ('x', 'y')}
    count = message.width * message.height
    if len(offsets) != 2 or not count or message.is_bigendian:
        return np.zeros((0, 2), dtype=np.float32)
    kind = np.dtype({'names': ['x', 'y'], 'formats': ['<f4', '<f4'], 'offsets': [offsets['x'], offsets['y']],
                     'itemsize': message.point_step})
    points = np.frombuffer(message.data, dtype=kind, count=count)
    return np.stack((points['x'], points['y']), axis=1)


def cloud_xyz(message):
    """(N, 3) x, y and z of a PointCloud2 whose x, y and z are 32-bit floats (RTAB-Map's map). No loop."""
    offsets = {f.name: f.offset for f in message.fields if f.datatype == 7 and f.name in ('x', 'y', 'z')}
    count = message.width * message.height
    if len(offsets) != 3 or not count or message.is_bigendian:
        return np.zeros((0, 3), dtype=np.float32)
    kind = np.dtype({'names': ['x', 'y', 'z'], 'formats': ['<f4'] * 3,
                     'offsets': [offsets['x'], offsets['y'], offsets['z']], 'itemsize': message.point_step})
    points = np.frombuffer(message.data, dtype=kind, count=count)
    return np.stack((points['x'], points['y'], points['z']), axis=1)


def odometry_row(message):
    """An Odometry as plain values: where (m, yaw in degrees), how fast (m/s ahead, deg/s turning), and
    whether it is lost (RTAB-Map then sends a pose of zeros with the variance LOST_COVARIANCE)."""
    p, q = message.pose.pose.position, message.pose.pose.orientation
    return {'frame': message.header.frame_id, 'child': message.child_frame_id,
            'x': protocol.clean(p.x, 3), 'y': protocol.clean(p.y, 3), 'z': protocol.clean(p.z, 3),
            'yaw': protocol.clean(math.degrees(yaw_of(q)), 1),
            'speed': r2(message.twist.twist.linear.x),
            'turn': protocol.clean(math.degrees(message.twist.twist.angular.z), 1),
            'lost': bool(message.pose.covariance[0] >= LOST_COVARIANCE)}


def path_row(message, limit):
    """A Path as {frame, n, length_m, points_cm}: at most `limit` of its points, evenly along it (the first
    and the last always), as [x, y, x, y, ...] in centimetres."""
    xy = np.array([(s.pose.position.x, s.pose.position.y) for s in message.poses], dtype=np.float64).reshape(-1, 2)
    xy = xy[np.isfinite(xy).all(axis=1)]
    length = float(np.hypot(*np.diff(xy, axis=0).T).sum()) if len(xy) > 1 else 0.0
    if len(xy) > limit:
        xy = xy[np.linspace(0, len(xy) - 1, int(limit)).astype(np.int64)]
    return {'frame': message.header.frame_id, 'n': len(message.poses), 'length_m': round(length, 1),
            'points_cm': np.rint(xy * 100.0).astype(np.int64).ravel().tolist()}


def name_of(key):
    """The stream whose input is `key` (an input subscribed to on demand)."""
    return next((stream for stream, entry in ON_DEMAND.items() if entry[0] == key), key)


def matching_qos(publishers):
    """KEPT when every publisher of a topic keeps its last message for late subscribers (a map, a costmap),
    so that it arrives at once; NEWEST otherwise: a KEPT subscription would not hear a publisher that does
    not keep it, or one that is best effort."""
    if publishers and all(p.qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL
                          and p.qos_profile.reliability == ReliabilityPolicy.RELIABLE for p in publishers):
        return KEPT
    return NEWEST


def turning(q):
    """The rotation matrix of a quaternion."""
    x, y, z, w = q.x, q.y, q.z, q.w
    return np.array([[1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)],
                     [2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)],
                     [2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)]])


def detections_3d(message, place=None):
    """A Detection3DArray as {'frame', 'rows'} of plain values.

    The detector reports in the optical frame of the camera (z ahead, x right, y down). `place` is
    (frame, rotation, translation) into a frame with x ahead and y left, from TF: with it the rows carry x, y, z
    and the bearing (left positive) in that frame. Without it the positions stay as they came and there is no
    bearing: none is made up from axes that are not known. The range is the distance from the camera in both
    cases, as it is written into the annotated picture. A sighting without a depth has no range."""
    rows = []
    for d in message.detections:
        if not d.results:
            continue
        p, size = d.bbox.center.position, d.bbox.size
        located = not (size.x == 0.0 and size.y == 0.0)
        distance = math.sqrt(p.x * p.x + p.y * p.y + p.z * p.z)
        x, y, z, bearing = p.x, p.y, p.z, None
        if place is not None:
            x, y, z = (float(v) for v in place[1] @ np.array([p.x, p.y, p.z]) + (place[2] if located else 0.0))
            bearing = protocol.clean(math.degrees(math.atan2(y, x)), 1)
        rows.append({'cls': d.results[0].hypothesis.class_id, 'score': r2(d.results[0].hypothesis.score),
                     'x': r2(x), 'y': r2(y), 'z': r2(z), 'range': r2(distance) if located else None,
                     'bearing': bearing})
    return {'frame': place[0] if place is not None else message.header.frame_id,
            'reported_in': message.header.frame_id, 'rows': rows}


class RosSide(Node):
    def __init__(self, gate):
        super().__init__('rover_dashboard')
        self.settings = params.Settings(self, TABLE, check=check, fixed=FIXED)
        s = self.settings
        self.gate = gate
        self.gate.set(s['mode'], 'parameter')
        self.steady = time.monotonic
        self.stats = system_stats.SystemStats()
        self.tf_buffer = Buffer(cache_time=Duration(seconds=5.0))
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.jobs = queue.Queue()                   # work handed over by the web half, done in this thread
        self.wanted = {name: -1e9 for name in ON_DEMAND}
        self.cloud_wanted = -1e9
        self.demand_subscriptions = {}
        self.sources = {key: streams.Source() for key in WATCHED}
        self.sources.update({entry[0]: streams.Source() for entry in ON_DEMAND.values()})
        own = ('health', 'diagnostics', 'poses', 'drive', 'gps', 'science', 'cameras', 'mapping',
               'manipulator')                       # made here
        self.sources.update({key: streams.Source() for key in own})
        self.watches = {key: health.Watch(s['expected_hz.' + key]) for key in WATCHED}
        self.watches.update({entry[0]: health.Watch() for entry in ON_DEMAND.values()})
        self.topics = {key: s[entry[0]] for key, entry in WATCHED.items()}
        self.node_reports = {}                      # status name: (level, message, values, time of arrival)
        self.remote_values, self.remote_asked = {}, 0.0
        self.mode_from_topic = False
        self.heard_at, self.others_since, self.others, self.unheard = -1e9, None, 0, ''
        self.sighting_places = {}                   # frame of the sightings: (frame, rotation, translation)
        self.summaries = {}                         # key of a grid or path: (sequence of its source, summary)
        self.odometry_lost_since = None
        self.depth_picture = depth_picture.DepthPicture()   # keeps the temporal filter's last picture
        self.drive = drive.Drive(hold_s=s['drive.hold_s'], speed=s['drive.speed'], curve=s['drive.curve'],
                                 accel=s['drive.accel'], coast=s['drive.coast'], brake=s['drive.brake'],
                                 drive_file=s['drive.file'], title=s['title'], clock=self.steady)
        if not s['drive.enabled']:
            self.drive.available, self.drive.reason = False, 'driving is switched off here (parameter drive.enabled)'
        elif not self.drive.available:
            self.get_logger().warning('no driving from the dashboard: %s' % self.drive.reason)
        self.arm = manipulator.Arm(manipulator.parse_joints(s['arm.joints']), enabled=s['arm.enabled'],
                                   hold_s=s['arm.hold_s'], ramp_s=s['arm.ramp_s'], level=s['arm.level'],
                                   command_topic=s['arm.command_topic'], state_topic=s['arm.state_topic'],
                                   clock=self.steady)
        self.track = gps.Track(s['gps.spacing_m'], s['gps.track_points'])
        self.targets = gps.parse_targets(s['map.targets'])
        self.science = science.Science(science.parse_channels(s['science.channels']), s['science.folder'],
                                       s['science.panorama_interval_s'], s['science.panorama_frames'],
                                       s['science.stitch_width'], clock=self.steady)
        self.cameras = cameras.Cameras(s['cameras.folder'], s['cameras.record_quality'], s['cameras.min_free_gb'],
                                       clock=self.steady)
        for key, (_, _, kind, _, qos, _) in WATCHED.items():
            self.create_subscription(kind, self.topics[key], lambda m, key=key: self.on_message(key, m), qos)
        self.create_subscription(DiagnosticArray, '/diagnostics', self.on_diagnostics, 50)
        self.create_subscription(String, s['drive.status_topic'], lambda m: self.drive.on_status(m.data), 20)
        self.create_subscription(NavSatFix, s['gps_topic'], self.on_gps, SENSOR)
        for channel in self.science.channels:
            kind, field = SCIENCE_MESSAGES[channel.type]
            self.create_subscription(kind, channel.topic, lambda m, key=channel.key, field=field: self.on_science(
                key, m, field), SENSOR)
        self.cmd_pub = self.create_publisher(Twist, s['drive.cmd_vel_topic'], 10)
        self.arm_pub = self.create_publisher(Bool, s['drive.arm_topic'], 10)
        self.drive_last, self.drive_ticks = self.steady(), 0
        # the robot arm: a publisher only when its joints are named, so that an arm that is not set up shows
        # on no topic at all
        self.jog_pub = self.create_publisher(JointState, s['arm.command_topic'], 10) if self.arm.available else None
        if self.arm.available and s['arm.state_topic']:
            self.create_subscription(JointState, s['arm.state_topic'],
                                     lambda m: self.arm.on_state(m.name, m.position), SENSOR)
        self.arm_last, self.arm_ticks = self.steady(), 0
        if s['mode_topic']:
            self.create_subscription(MissionMode, s['mode_topic'], self.on_mode, KEPT)
        node = s['detector_node']
        self.set_client = self.create_client(SetParameters, '/%s/set_parameters' % node)
        self.get_client = self.create_client(GetParameters, '/%s/get_parameters' % node)
        self.diagnostics_pub = self.create_publisher(DiagnosticArray, '/diagnostics', 10)
        self.link_report = lambda: {}               # replaced by the web half: what it sends
        clock = Clock(clock_type=ClockType.STEADY_TIME)        # so that status is reported while time stands still
        self.create_timer(0.05, self.do_jobs, clock=clock)
        self.create_timer(0.2, self.every_fifth, clock=clock)
        self.create_timer(0.5, self.publish_health, clock=clock)
        self.create_timer(1.0, self.every_second, clock=clock)
        self.create_timer(1.0 / s['drive.rate_hz'], self.drive_tick, clock=clock)
        self.create_timer(1.0 / s['arm.rate_hz'], self.arm_tick, clock=clock)
        self.get_logger().info('dashboard backend: mode %s, budget %.0f kbit/s, audit trail %s'
                               % (self.gate.mode, s['budget_bps'] / 1000.0, s['audit.folder'] or 'off'))

    # ---- input -----------------------------------------------------------------------------------------

    def on_message(self, key, message):
        now = self.steady()
        stamp = seconds(message.header.stamp) if hasattr(message, 'header') else 0.0
        latency = self.get_clock().now().nanoseconds * 1e-9 - stamp if stamp > 0.0 else None
        self.sources[key].put(message, stamp, now)
        self.watches[key].on_message(now, latency)
        self.heard_at = now
        if key in CAMERA_INPUTS:
            self.cameras.on_frame(key, message, now)

    def on_diagnostics(self, message):
        now = self.steady()
        for status in message.status:
            self.node_reports[status.name] = (level_of(status), status.message,
                                              [[v.key, v.value] for v in status.values], now)
            if status.name != OWN_REPORT:
                self.heard_at = now

    def on_mode(self, message):
        mode = MODE_OF.get(message.mode)
        if mode is None:
            self.get_logger().error('mode %d on %s is not a mission mode' % (message.mode,
                                                                             self.settings['mode_topic']))
            return
        self.mode_from_topic = True
        self.set_mode(mode, 'topic: %s' % (message.source or 'unnamed'))

    def on_gps(self, message):
        status = message.status
        self.track.add(message.latitude, message.longitude, message.altitude, status.status, status.service,
                       list(message.position_covariance), message.position_covariance_type,
                       seconds(message.header.stamp), self.steady())

    def on_science(self, key, message, field):
        stamp = seconds(message.header.stamp) if hasattr(message, 'header') else 0.0
        self.science.on_value(key, getattr(message, field), stamp)

    # ---- the drive ---------------------------------------------------------------------------------------

    def drive_tick(self):
        """drive.rate_hz times a second: the vehicle model one step on, and what it asks for published."""
        now = self.steady()
        dt, self.drive_last = min(0.2, max(0.0, now - self.drive_last)), now
        if self.gate.read_only:
            self.drive.halt('AUTONOMOUS: driving from the dashboard ended')
        twist, arms = self.drive.step(dt)
        for on in arms:
            self.arm_pub.publish(Bool(data=on))
        if twist is not None:
            message = Twist()
            message.linear.x, message.angular.z = float(twist[0]), float(twist[1])
            self.cmd_pub.publish(message)
        self.drive_ticks += 1
        if self.drive_ticks % max(1, int(round(self.settings['drive.rate_hz'] / 10.0))) == 0:
            self.sources['drive'].put(self.drive.telemetry(), self.get_clock().now().nanoseconds * 1e-9, now)

    def drive_request(self, who, kind, wanted):
        """A key, arming or speed request of the browser `who`. '' or why not. Any thread."""
        if kind == 'drive':
            return self.drive.keys(who, wanted['keys'])
        if kind == 'arm':
            return self.drive.arm(who, wanted['on'])
        return self.drive.speed(who, wanted['level'])

    def release_browser(self, who, why):
        """The browser `who` went away: a drive of its own ends. True if the rover was stopped and disarmed."""
        return self.drive.release(who, why)

    # ---- the robot arm -----------------------------------------------------------------------------------

    def arm_tick(self):
        """arm.rate_hz times a second: what the arm is asked to do published, and the page's read-outs made."""
        now = self.steady()
        dt, self.arm_last = min(0.2, max(0.0, now - self.arm_last)), now
        if self.gate.read_only:
            self.arm.halt('AUTONOMOUS: moving the arm from the dashboard ended')
        shares = self.arm.step(dt)
        if shares is not None and self.jog_pub is not None:
            message = JointState()
            message.header.stamp = self.get_clock().now().to_msg()
            message.name, message.velocity = list(self.arm.joints), [float(share) for share in shares]
            self.jog_pub.publish(message)
        self.arm_ticks += 1
        if self.arm_ticks % max(1, int(round(self.settings['arm.rate_hz'] / 10.0))) == 0:
            self.sources['manipulator'].put(self.arm.telemetry(), self.get_clock().now().nanoseconds * 1e-9, now)

    def manipulator_request(self, who, wanted):
        """A request of the ARM page from the browser `who`. '' or why not. Any thread."""
        if wanted['action'] == 'jog':
            return self.arm.jog(who, wanted['held'])
        if wanted['action'] == 'enable':
            return self.arm.enable(who, wanted['on'])
        return self.arm.speed(who, wanted['level'])

    def release_manipulator(self, who, why):
        """The browser `who` went away. True if that stopped and disabled the robot arm."""
        return self.arm.release(who, why)

    # ---- ABEx --------------------------------------------------------------------------------------------

    def camera_picture(self):
        """The newest picture of the drive camera (JPEG bytes as the camera made it), or LookupError."""
        _, message, _, arrived = self.sources['drive_image'].latest
        if message is None or self.steady() - arrived > science.FRAME_FRESH_S:
            self.want('drive_video')
            raise LookupError('no picture from the drive camera (%s) in the last second: is its video on, does '
                              'the camera run?' % self.settings['drive_video_topic'])
        return bytes(message.data)

    def science_request(self, wanted):
        """An ABEx request: ('' or why not, more for the answer). Worker thread: it writes to the disk."""
        action, records = wanted['action'], self.science
        fix, why = self.track.current(self.steady())
        try:
            if action == 'site':
                number = records.new_site(wanted['name'], fix, why)
                return '', {'site': number, 'position': why or 'GNSS fix'}
            if action == 'locate':
                records.locate(wanted['site'], fix, why)
                return '', {}
            if action == 'reading':
                return '', {'values': records.log_readings(wanted['site'])}
            if action == 'photo':
                name, size = records.photo(wanted['site'], self.camera_picture(), fix, why)
                return '', {'file': name, 'size': size}
            if action == 'panorama' and wanted['run']:
                number = records.start_panorama(wanted['site'], wanted['heading'], fix, why)
                self.want('drive_video')
                return '', {'panorama': number}
            if action == 'panorama':
                records.stop_panorama()
                return '', {}
            if action == 'cancel':
                records.cancel_panorama()
                return '', {}
            if action == 'note':
                records.note(wanted['site'], wanted['text'])
                return '', {}
            records.new_expedition()
            return '', {}
        except (LookupError, OSError) as exc:
            return str(exc), {}

    # ---- CAMERA page -------------------------------------------------------------------------------------

    def camera_topic(self, stream):
        return self.settings['colour_topic' if stream == 'd455_video' else ON_DEMAND[stream][1]]

    def camera_sources(self, now):
        """What is known of each tile's camera: its name and state as the `cameras` node reports them on
        /diagnostics (the D455's from its colour topic), and how fast its pictures arrive here."""
        reports = {}
        for name, (level, message, values, arrived) in self.node_reports.items():
            if name.startswith('cameras:') and now - arrived < 5.0:
                found = dict(values)
                reports[found.get('topic', '')] = {'name': found.get('camera', ''), 'device': found.get('device', ''),
                                                   'text': message, 'level': level}
        known = {}
        for stream in cameras.STREAMS:
            key = cameras.SOURCE[stream]
            watch = self.watches[key]
            entry = dict(reports.get(self.camera_topic(stream)) or {})
            if stream == 'd455_video' and not entry:
                entry = {'name': 'Intel RealSense D455', 'device': '', 'level': None,
                         'text': 'colour %s' % ('%.1f Hz' % self.watches['colour_info'].rate(now)
                                                if self.watches['colour_info'].total else 'not published')}
            entry['topic'] = self.camera_topic(stream)
            entry['hz'] = protocol.clean(watch.rate(now), 1) if watch.total else None
            known[stream] = entry
        return known

    def camera_request(self, wanted):
        """A photo or recording request of the CAMERA page: ('' or why not, more for the answer). Worker
        thread: it writes to the disk."""
        stream, records = wanted['stream'], self.cameras
        try:
            if wanted['action'] == 'photo':
                _, message, _, arrived = self.sources[cameras.SOURCE[stream]].latest
                age = None if message is None else self.steady() - arrived
                if age is None or age > cameras.FRESH_S:
                    self.want(stream)
                name, size, width, height = records.photo(stream, message, age)
                return '', {'file': name, 'size': size, 'w': width, 'h': height}
            if wanted['on']:
                name = records.start(stream)
                self.want(stream)
                return '', {'file': name}
            return '', {'recording': records.stop(stream)}     # its own 'reason': why it stopped by itself
        except (LookupError, OSError) as exc:
            return str(exc), {}

    def camera_file(self, name):
        """A recording or photo of the CAMERA page: (open file, size, media type). Worker thread."""
        return self.cameras.open_file(name)

    def science_archive(self):
        """The ABEx records as a ZIP: (open file, size, name). Worker thread."""
        return self.science.archive()

    def science_picture(self, name):
        """A photo or panorama of the ABEx records: (open file, size). Worker thread."""
        return self.science.open_picture(name)

    # ---- work for the web half, done in the ROS thread -------------------------------------------------

    def call(self, function, *arguments):
        """Run function(*arguments) in the ROS thread; the result arrives in the returned future."""
        future = concurrent.futures.Future()
        self.jobs.put((future, function, arguments))
        return future

    def do_jobs(self):
        while True:
            try:
                future, function, arguments = self.jobs.get_nowait()
            except queue.Empty:
                return
            try:
                future.set_result(function(*arguments))
            except Exception as exc:        # noqa: B902 handed to the caller
                future.set_exception(exc)

    def set_mode(self, mode, source):
        """Set the mission mode and keep the `mode` parameter the same. Call in the ROS thread."""
        if self.settings['mode'] != mode:
            self.set_parameters([Parameter('mode', value=mode)])
        if self.gate.set(mode, source):
            self.get_logger().info('mission mode %s (%s)' % (mode, source))
            if self.gate.read_only:
                self.drive.halt('AUTONOMOUS: driving from the dashboard ended')
        return ''

    def set_own(self, name, value):
        """Set one of the backend's own parameters. Returns '' or why it was refused."""
        default = TABLE[name][0]
        value = type(default)(value) if isinstance(default, (int, float)) and not isinstance(default, bool) \
            else value
        result = self.set_parameters([Parameter(name, value=value)])[0]
        return '' if result.successful else (result.reason or 'refused')

    def set_remote(self, node, parameter, value, done):
        """Ask another node to set one of its parameters; done(reason) is called with '' or why not."""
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

    # ---- large inputs, only while wanted ---------------------------------------------------------------

    def want(self, stream):
        """Called by the web half while a browser has the stream switched on, and here while a camera is
        recorded. Any thread."""
        if stream == 'cloud':
            self.cloud_wanted = self.steady()
        stream = SHARED.get(stream, stream)
        if stream in self.wanted:
            self.wanted[stream] = self.steady()

    def every_fifth(self):
        now = self.steady()
        if self.settings['mode'] != self.gate.mode:     # set on the rover: the way out of AUTONOMOUS
            self.set_mode(self.settings['mode'], 'parameter')
        for stream, (key, parameter, _, kind) in ON_DEMAND.items():
            needed = now - self.wanted[stream] < IDLE_S
            if needed and stream not in self.demand_subscriptions:
                topic = self.settings[parameter]
                self.demand_subscriptions[stream] = self.create_subscription(
                    kind, topic, lambda m, key=key: self.on_message(key, m),
                    matching_qos(self.get_publishers_info_by_topic(topic)))
            elif not needed and stream in self.demand_subscriptions:
                self.destroy_subscription(self.demand_subscriptions.pop(stream))
        self.publish_poses()
        self.publish_mapping(now)
        for stream in self.cameras.recording():         # a camera being recorded stays subscribed
            self.want(stream)
        if self.science.taking_now():
            self.want('drive_video')
            sequence, message, _, arrived = self.sources['drive_image'].latest
            self.science.take(sequence, None if message is None else message.data, arrived)
        self.sources['science'].put(self.science.document(), self.get_clock().now().nanoseconds * 1e-9, now)
        for key in ('objects_3d', 'markers'):
            message = self.sources[key].latest[1]
            if message is not None and message.header.frame_id:
                self.sighting_places[message.header.frame_id] = self.place_of(message.header.frame_id)

    # ---- what the ROS thread prepares ------------------------------------------------------------------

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
        yaw = round(yaw_of(t.rotation), 4)
        if planar:
            return [round(t.translation.x, 3), round(t.translation.y, 3), yaw]
        return [round(t.translation.x, 3), round(t.translation.y, 3), round(t.translation.z, 3), yaw]

    def place_of(self, frame):
        """(frame, rotation, translation) that takes points of `frame` into the rover's frame, or into the
        camera's body frame while the rover's is not in TF (sensors on a bench); None if TF has neither."""
        for target in (self.settings['base_frame'], self.settings['camera_frame']):
            if target == frame:
                return target, np.eye(3), np.zeros(3)
            try:
                t = self.tf_buffer.lookup_transform(target, frame, Time()).transform
            except TransformException:
                continue
            return target, turning(t.rotation), np.array([t.translation.x, t.translation.y, t.translation.z])
        return None

    def publish_poses(self):
        s = self.settings
        base = s['base_frame']
        document = {'base': base,
                    'base_in': {s['odom_frame']: self.pose(s['odom_frame'], base),
                                s['map_frame']: self.pose(s['map_frame'], base)},
                    'in_base': {s['camera_frame']: self.pose(base, s['camera_frame'], planar=False)}}
        self.sources['poses'].put(document, self.get_clock().now().nanoseconds * 1e-9, self.steady())

    def summary(self, key, make):
        """make(message) of the newest message of a source, made again only when a new one has come."""
        sequence, message, _, _ = self.sources[key].latest
        if message is None:
            return None
        kept = self.summaries.get(key)
        if kept is None or kept[0] != sequence:
            kept = self.summaries[key] = (sequence, make(message))
        return kept[1]

    def grid_summary(self, message):
        info = message.info
        summary = {'frame': message.header.frame_id, 'w': info.width, 'h': info.height,
                   'res': round(info.resolution, 4)}
        summary.update(encoders.grid_numbers(np.frombuffer(message.data, dtype=np.int8), info.resolution))
        return summary

    def publish_mapping(self, now):
        """What the MAPPING page shows besides the maps: the odometry, the map's path, and for each map
        whether it is there, how large and how old. The maps themselves are streams of their own."""
        s, document = self.settings, {}
        message, _ = self.fresh('odometry')
        odometry = None if message is None else odometry_row(message)
        if odometry is not None:
            odometry['age'] = protocol.clean(now - self.sources['odometry'].latest[3], 2)
            if not odometry['lost']:
                self.odometry_lost_since = None
            elif self.odometry_lost_since is None:
                self.odometry_lost_since = now
            if odometry['lost']:
                odometry['lost_s'] = protocol.clean(now - self.odometry_lost_since, 1)
        document['odometry'] = odometry
        document['path'] = self.summary('map_path', lambda m: path_row(m, s['mapping.path_points']))
        parts = {}
        for name, key, parameter in (('map', 'map_grid', 'map_topic'),
                                     ('global', 'global_costmap', 'global_costmap_topic'),
                                     ('local', 'local_costmap', 'local_costmap_topic'),
                                     ('cloud', 'map_cloud', 'map_cloud_topic')):
            topic = s[parameter]
            part = {'topic': topic, 'publishers': self.count_publishers(topic),
                    'subscribed': key in WATCHED or name_of(key) in self.demand_subscriptions}
            arrived = self.sources[key].latest[3]
            part['age'] = protocol.clean(now - arrived, 1) if self.sources[key].latest[1] is not None else None
            if name == 'cloud':
                part['points'] = self.summary(key, lambda m: m.width * m.height)
            else:
                part['grid'] = self.summary(key, self.grid_summary)
            parts[name] = part
        document['maps'] = parts
        document['topics'] = {'odometry': s['odometry_topic'], 'path': s['map_path_topic']}
        document['frames'] = {'odom': s['odom_frame'], 'map': s['map_frame']}
        self.sources['mapping'].put(document, self.get_clock().now().nanoseconds * 1e-9, now)

    def transform_rows(self):
        """The transforms the system needs: is each one there, and how old."""
        s = self.settings
        now = self.get_clock().now().nanoseconds * 1e-9
        rows = []
        for parent, child, needed_by in ((s['base_frame'], s['camera_frame'], 'camera, terrain, mapping'),
                                         (s['odom_frame'], s['base_frame'], 'odometry, local costmap'),
                                         (s['map_frame'], s['odom_frame'],
                                          'map, global costmap, object map, GPS tags')):
            if parent == child:         # one frame under two names (a setup without "map"): no transform
                continue
            row = {'parent': parent, 'child': child, 'needed_by': needed_by, 'ok': False, 'age': None}
            try:
                found = self.tf_buffer.lookup_transform(parent, child, Time())
                stamp = seconds(found.header.stamp)
                row['ok'] = True
                row['age'] = protocol.clean(max(0.0, now - stamp), 2) if stamp > 0.0 else None
            except TransformException:
                pass
            rows.append(row)
        return rows

    def publish_health(self):
        s, now = self.settings, self.steady()
        limits = {'warn_share': s['health.warn_share'], 'stale_s': s['health.stale_s'], 'lost_s': s['health.lost_s']}
        rows, parts = [], {name: [] for name in COMPONENT_NODES}
        for key, (_, _, _, _, _, component) in WATCHED.items():
            watch, expected = self.watches[key], s['expected_hz.' + key]
            age, rate = watch.age(now), watch.rate(now)
            publishers = self.count_publishers(self.topics[key])
            state, text = health.topic_state(watch.total, age, rate, expected, publishers, limits)
            rows.append({'key': key, 'topic': self.topics[key], 'state': state, 'text': text,
                         'hz': protocol.clean(rate, 1), 'expected': expected, 'age': protocol.clean(age, 2)
                         if age is not None else None, 'publishers': publishers,
                         'latency_ms': protocol.clean(watch.latency_s * 1000.0, 0)
                         if watch.latency_s is not None else None, 'count': watch.total})
            parts[component].append((key, state, text))
        for stream, component in PRESENT_FOR.items():
            topic = s[ON_DEMAND[stream][1]]
            there = self.count_publishers(topic) > 0
            parts[component].append((stream, health.CONNECTED if there else health.DISCONNECTED,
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
        located = [t for t in transforms if t['parent'] in (s['map_frame'], s['odom_frame'])]
        missing = ['%s -> %s' % (t['parent'], t['child']) for t in located if not t['ok']]
        components['localisation'] = {
            'state': health.DISCONNECTED if len(missing) == len(located) else
            health.ERROR if missing else health.CONNECTED,
            'text': ('no transform ' + ', '.join(missing)) if missing or not located else
            ' -> '.join([located[-1]['parent']] + [t['child'] for t in reversed(located)]) + ' in TF'}
        nodes = self.get_node_names()
        components['ros2'] = {'state': health.ERROR if self.unheard else health.CONNECTED,
                              'text': self.unheard or '%d nodes, domain %s'
                              % (len(nodes), os.environ.get('ROS_DOMAIN_ID', '0'))}
        whole = [(name, components[name]['state'], components[name]['text']) for name in PERCEPTION]
        state, text = health.worst(whole)
        components['perception'] = {'state': state, 'text': text}
        document = {'components': components, 'topics': rows, 'transforms': transforms,
                    'remote': self.remote_values, 'unheard': self.unheard}
        self.sources['health'].put(document, self.get_clock().now().nanoseconds * 1e-9, now)

    def every_second(self):
        now = self.steady()
        if now - self.remote_asked > 5.0:
            self.remote_asked = now
            self.ask_remote()
        for name in [n for n, report in self.node_reports.items() if now - report[3] > 60.0]:
            del self.node_reports[name]
        nodes = [{'name': name, 'level': level, 'message': message, 'age': protocol.clean(now - arrived, 1),
                  'values': values}
                 for name, (level, message, values, arrived) in sorted(self.node_reports.items())]
        inputs = [{'stream': stream, 'subscribed': stream in self.demand_subscriptions,
                   'hz': protocol.clean(self.watches[entry[0]].rate(now), 1)}
                  for stream, entry in ON_DEMAND.items()]
        document = {'nodes': nodes, 'system': self.stats.read(), 'inputs': inputs}
        self.sources['diagnostics'].put(document, self.get_clock().now().nanoseconds * 1e-9, now)
        place = self.track.document(now, self.targets, self.settings['gps_topic'])
        place['sites'] = [[site['number'], site['name'], site['lat'], site['lon']]
                          for site in self.science.document()['sites'] if site['lat'] is not None]
        self.sources['gps'].put(place, self.get_clock().now().nanoseconds * 1e-9, now)
        self.sources['cameras'].put(self.cameras.document(self.camera_sources(now), now),
                                    self.get_clock().now().nanoseconds * 1e-9, now)
        self.listen_check(now)
        self.publish_diagnostics()

    def listen_check(self, now):
        """Notice when nodes are there for ROS and yet nothing of theirs arrives. Seen once, after the
        backend had been killed with -9 and started again: every topic then read "no messages" although the
        perception ran. A stop with Ctrl-C and a new start ended it."""
        mine = self.get_name()
        self.others = len({(i.node_namespace, i.node_name) for i in self.get_publishers_info_by_topic('/diagnostics')
                           if i.node_name != mine})
        if not self.others:
            self.others_since = None
        elif self.others_since is None:
            self.others_since = now
        was = self.unheard
        if health.unheard(self.others_since, self.heard_at, now, UNHEARD_S):
            there = '1 other node is' if self.others == 1 else '%d other nodes are' % self.others
            self.unheard = ('%s there, but nothing has arrived from any for %.0f s: stop the dashboard on the '
                            'rover with Ctrl-C and start it again'
                            % (there, now - max(self.others_since, self.heard_at)))
            if not was:
                self.get_logger().error('%s there, but nothing arrives from any. The dashboard shows no data; '
                                        'the nodes themselves are not affected. Stop this node with Ctrl-C and '
                                        'start it again.' % there)
        else:
            self.unheard = ''
            if was:
                self.get_logger().info('messages of the other nodes arrive again')

    def drive_summary(self):
        if not self.drive.available:
            return 'not available: ' + self.drive.reason
        driver = self.drive.driving(self.steady())
        return '%s, %s' % ('armed' if self.drive.armed() else 'disarmed',
                           'driven by %s' % driver if driver else 'nobody drives')

    def publish_diagnostics(self):
        report = self.link_report()
        level = DiagnosticStatus.OK
        summary = '%d browser(s), %.0f of %.0f kbit/s' % (
            report.get('clients', 0), report.get('bps', 0.0) / 1e3, self.settings['budget_bps'] / 1e3)
        if report.get('audit_problem'):
            level, summary = DiagnosticStatus.WARN, 'audit trail is not written: ' + report['audit_problem']
        if self.unheard:
            level, summary = DiagnosticStatus.ERROR, self.unheard
        values = [('mode', '%s (%s)' % (self.gate.mode, self.gate.source)),
                  ('read-only', str(self.gate.read_only).lower()),
                  ('browsers connected', str(report.get('clients', 0))),
                  ('sent, kbit/s', '%.0f' % (report.get('bps', 0.0) / 1e3)),
                  ('budget, kbit/s', '%.0f' % (self.settings['budget_bps'] / 1e3)),
                  ('frames held back for the budget', str(report.get('dropped_budget', 0))),
                  ('frames held back for a slow link', str(report.get('dropped_link', 0))),
                  ('requests accepted / rejected', '%d / %d' % (report.get('accepted', 0),
                                                                report.get('rejected', 0))),
                  ('audit entries written / lost', '%d / %d' % (report.get('audit_written', 0),
                                                                report.get('audit_lost', 0))),
                  ('large inputs subscribed to', ', '.join(sorted(self.demand_subscriptions)) or 'none'),
                  ('drive', self.drive_summary())]
        status = DiagnosticStatus(level=level, name='rover_dashboard: backend of the dashboard', message=summary,
                                  hardware_id='rover_dashboard',
                                  values=[KeyValue(key=k, value=v) for k, v in values])
        message = DiagnosticArray(status=[status])
        message.header.stamp = self.get_clock().now().to_msg()
        self.diagnostics_pub.publish(message)

    # ---- frames, built in worker threads of the web half -----------------------------------------------

    def feeds(self):
        """stream: (the sources it is made from, the function that makes (stamp, description, payload))."""
        src = self.sources
        return {
            'diagnostics': ((src['diagnostics'],), self.ready('diagnostics')),
            'poses': ((src['poses'],), self.ready('poses')),
            'objects': ((src['object_map'], src['markers'], src['objects_3d']), self.build_objects),
            'obstacles': ((src['terrain_obstacles'], src['no_go_points']), self.build_obstacles),
            'costmap': ((src['local_costmap'],), self.build_costmap),
            'terrain_grid': ((src['terrain_grid'],), self.build_terrain_grid),
            'mapping': ((src['mapping'],), self.ready('mapping')),
            'map_grid': ((src['map_grid'],), self.grid_builder('map_grid')),
            'global_costmap': ((src['global_costmap'],), self.grid_builder('global_costmap')),
            'map_cloud': ((src['map_cloud'],), self.build_map_cloud),
            'detections': ((src['detections_image'],), self.build_detections),
            'rgb': ((src['colour_image'],), self.build_rgb),
            'depth': ((src['depth_image'],), self.build_depth),
            'cloud': ((src['depth_image'],), self.build_cloud),
            'drive': ((src['drive'],), self.ready('drive')),
            'drive_video': ((src['drive_image'],), self.build_drive_video),
            'gps': ((src['gps'],), self.ready('gps')),
            'science': ((src['science'],), self.ready('science')),
            'd455_video': ((src['colour_image'],), self.build_d455_video),
            'cam3': ((src['cam3_image'],), self.camera_builder('cam3_image')),
            'cam4': ((src['cam4_image'],), self.camera_builder('cam4_image')),
            'cam5': ((src['cam5_image'],), self.camera_builder('cam5_image')),
            'cam6': ((src['cam6_image'],), self.camera_builder('cam6_image')),
            'cameras': ((src['cameras'],), self.ready('cameras')),
            'manipulator': ((src['manipulator'],), self.ready('manipulator')),
        }

    def ready(self, key):
        def build():
            _, document, stamp, _ = self.sources[key].latest
            return None if document is None else (stamp, None, document)
        return build

    def fresh(self, key, limit_s=None):
        """The newest message of a source, or None when there is none or it is older than the limit."""
        _, message, stamp, arrived = self.sources[key].latest
        limit_s = self.settings['health.lost_s'] if limit_s is None else limit_s
        if message is None or self.steady() - arrived > limit_s:
            return None, 0.0
        return message, stamp

    def build_obstacles(self):
        """The depth camera's obstacles (raised ones, drops) and the no-go cells of the detector."""
        document = {'terrain': None, 'no_go': None}
        message, stamp = self.fresh('terrain_obstacles')
        if message is not None:
            document['terrain'] = {'frame': message.header.frame_id, 'degraded': bool(message.degraded),
                                   'rows': obstacle_rows(message), 'closest': closest(message)}
        points, _ = self.fresh('no_go_points', self.settings['health.stale_s'] + 1.0)
        if points is not None:
            cell = self.settings['no_go.cell_m']
            document['no_go'] = {'frame': points.header.frame_id, 'cell_m': cell,
                                 'cells_cm': encoders.cells(cloud_xy(points), cell)}
        return stamp, None, document

    def build_costmap(self):
        message, stamp = self.fresh('local_costmap')
        if message is None:
            return stamp, None, {'grid': None}
        info = message.info
        cells = np.frombuffer(message.data, dtype=np.int8)
        return stamp, None, {'grid': {
            'frame': message.header.frame_id, 'w': info.width, 'h': info.height,
            'res': round(info.resolution, 4), 'x': round(info.origin.position.x, 3),
            'y': round(info.origin.position.y, 3), 'lethal': int((cells >= 100).sum()),
            'runs': encoders.runs(cells)}}

    def build_terrain_grid(self):
        message, stamp = self.fresh('terrain_grid')
        if message is None:
            return None
        info = message.info
        description = {'frame': message.header.frame_id, 'w': info.width, 'h': info.height,
                       'res': round(info.resolution, 4), 'x': round(info.origin.position.x, 3),
                       'y': round(info.origin.position.y, 3), 'unknown': encoders.UNKNOWN}
        return stamp, description, encoders.grid_png(message.data, info.width, info.height)

    def grid_builder(self, key):
        """The map or the global costmap as a PNG of one byte per cell (255 unknown), at most
        mapping.max_cells a side. A map is not live video: an old one is sent all the same, with its age."""
        def build():
            message, stamp = self.fresh(key, 1e9)
            if message is None:
                return None
            info = message.info
            cells, width, height, factor = encoders.coarser(np.frombuffer(message.data, dtype=np.int8), info.width,
                                                            info.height, self.settings['mapping.max_cells'])
            description = {'frame': message.header.frame_id, 'w': width, 'h': height,
                           'res': round(info.resolution * factor, 4), 'x': round(info.origin.position.x, 3),
                           'y': round(info.origin.position.y, 3), 'unknown': encoders.UNKNOWN, 'factor': factor,
                           'of': [info.width, info.height],
                           'yaw': round(yaw_of(info.origin.orientation), 4)}
            return stamp, description, encoders.grid_png(cells, width, height)
        return build

    def build_map_cloud(self):
        """RTAB-Map's 3D map, at most mapping.cloud_points of its points (an old one is sent all the same)."""
        message, stamp = self.fresh('map_cloud', 1e9)
        if message is None:
            return None
        points, description = encoders.map_points(cloud_xyz(message), self.settings['mapping.cloud_points'])
        description.update({'frame': message.header.frame_id, 'axes': 'as the frame: x ahead, y left, z up'})
        return stamp, description, points.tobytes()

    def build_objects(self):
        document = {'map': None, 'markers': None, 'sightings': None}
        newest = 0.0
        message, stamp = self.fresh('object_map', 1e9)
        if message is not None:
            newest = stamp
            document['map'] = {'run': message.run_id, 'frame': message.header.frame_id, 'objects': [{
                'id': o.id, 'cls': o.class_name, 'conf': r2(o.confidence),
                'x': r2(o.position.x), 'y': r2(o.position.y), 'z': r2(o.position.z),
                'sigma': r2(math.sqrt(max(o.covariance[0], o.covariance[4], 0.0))),
                'lat': protocol.clean(o.latitude, 7), 'lon': protocol.clean(o.longitude, 7), 'geo': o.geo_source,
                'n': o.observation_count, 'first': round(seconds(o.first_seen), 1),
                'last': round(seconds(o.last_seen), 1), 'photo': bool(o.snapshot_path),
            } for o in message.objects]}
        for name, key in (('markers', 'markers'), ('sightings', 'objects_3d')):
            message, stamp = self.fresh(key, self.settings['health.stale_s'] + 1.0)
            if message is not None:
                newest = max(newest, stamp)
                document[name] = detections_3d(message, self.sighting_places.get(message.header.frame_id))
        return newest, None, document

    def photographs(self):
        """{object id: path of its photograph} of the newest object map, and the run's name."""
        _, message, _, _ = self.sources['object_map'].latest
        if message is None:
            return '', {}
        return message.run_id, {o.id: o.snapshot_path for o in message.objects if o.snapshot_path}

    def build_detections(self):
        message, stamp = self.fresh('detections_image')
        if message is None:
            return None
        data, description = encoders.jpeg_again(message.data, self.settings['jpeg.height'],
                                                self.settings['jpeg.quality'])
        return stamp, description, data

    def build_rgb(self):
        message, stamp = self.fresh('colour_image')
        if message is None:
            return None
        image = encoders.picture(message.height, message.width, message.encoding, message.step, message.data)
        data, description = encoders.jpeg(image, self.settings['jpeg.height'], self.settings['jpeg.quality'])
        return stamp, description, data

    def build_depth(self):
        message, stamp = self.fresh('depth_image')
        if message is None:
            return None
        s = self.settings
        depth = encoders.picture(message.height, message.width, message.encoding, message.step, message.data)
        coloured, description = self.depth_picture.make(
            depth, s['depth.unit_m'], stamp if stamp > 0.0 else self.steady(), decimation=s['depth.decimation'],
            spatial=s['depth.spatial'], spatial_alpha=s['depth.spatial_alpha'],
            spatial_delta=s['depth.spatial_delta'], spatial_iterations=s['depth.spatial_iterations'],
            temporal=s['depth.temporal'], temporal_alpha=s['depth.temporal_alpha'],
            temporal_delta=s['depth.temporal_delta'], persistence=s['depth.temporal_persistence'],
            hole_filling=s['depth.hole_filling'], scale=s['depth.scale'], min_m=s['depth.min_m'],
            max_m=s['depth.max_m'], colour_map=s['depth.colour_map'], rows=s['jpeg.height'],
            speckle_px=s['depth.speckle_px'])
        data, size = encoders.jpeg(coloured, s['jpeg.height'], s['jpeg.quality'])
        description.update(size)
        return stamp, description, data

    def build_drive_video(self):
        message, stamp = self.fresh('drive_image', 1.0)        # an older picture is not live video
        if message is None:
            return None
        data, description = encoders.jpeg_again(message.data, self.settings['drive_video.height'],
                                                self.settings['drive_video.quality'])
        return stamp, description, data

    def build_d455_video(self):
        """The D455's colour picture at its own size (at most cameras.height), for the CAMERA page."""
        message, stamp = self.fresh('colour_image', 1.0)
        if message is None:
            return None
        image = encoders.picture(message.height, message.width, message.encoding, message.step, message.data)
        data, description = encoders.jpeg(image, self.settings['cameras.height'], self.settings['cameras.quality'])
        return stamp, description, data

    def camera_builder(self, key):
        def build():
            message, stamp = self.fresh(key, 1.0)            # an older picture is not live video
            if message is None:
                return None
            data, description = encoders.jpeg_again(message.data, self.settings['cameras.height'],
                                                    self.settings['cameras.quality'])
            return stamp, description, data
        return build

    def build_cloud(self):
        message, stamp = self.fresh('depth_image')
        info, _ = self.fresh('depth_info')
        if message is None or info is None:
            return None
        depth = encoders.picture(message.height, message.width, message.encoding, message.step, message.data)
        points, description = encoders.cloud_points(depth, self.settings['depth.unit_m'], info.k[0], info.k[4],
                                                    info.k[2], info.k[5], self.settings['cloud.points'])
        description.update({'frame': message.header.frame_id, 'axes': 'x ahead, y left, z up, from the lens'})
        return stamp, description, points.tobytes()

    def close(self):
        self.stats.close()
        self.science.close()
        self.cameras.close()
