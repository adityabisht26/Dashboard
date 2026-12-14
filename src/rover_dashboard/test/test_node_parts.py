"""The parts of the backend's ROS half that need no running ROS system."""
import array
import math
import os

import numpy as np
import yaml
from geometry_msgs.msg import Point, PoseStamped, Vector3
from nav_msgs.msg import Odometry, Path
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import PointCloud2, PointField
from std_msgs.msg import Header
from vision_msgs.msg import Detection3D, Detection3DArray, ObjectHypothesisWithPose

from rover_dashboard import command_gate, dashboard_check, params, protocol, ros_side
from rover_interfaces.msg import Obstacle, ObstacleArray

CONFIG = os.path.join(os.path.dirname(__file__), '..', 'config', 'dashboard.yaml')


def defaults():
    return {name: entry[0] for name, entry in ros_side.TABLE.items()}


def test_the_parameter_file_names_every_parameter_and_only_those():
    with open(CONFIG) as source:
        values = yaml.safe_load(source)['rover_dashboard']['ros__parameters']
    assert set(values) == set(ros_side.TABLE)
    assert params.range_problems(ros_side.TABLE, values) == []
    assert ros_side.check(values) == []
    assert values == defaults()


def test_parameters_that_contradict_each_other_are_refused():
    assert ros_side.check(defaults()) == []
    assert 'mode' in ros_side.check(dict(defaults(), mode='PARKED'))[0]
    assert 'cannot be switched' in ros_side.check(dict(defaults(), **{'streams.on_at_start': ['rgb', 'status']}))[0]
    assert 'depth.max_m' in ros_side.check(dict(defaults(), **{'depth.max_m': 0.0}))[0]
    assert 'depth.scale' in ros_side.check(dict(defaults(), **{'depth.scale': 'log'}))[0]
    assert 'depth.hole_filling' in ros_side.check(dict(defaults(), **{'depth.hole_filling': 'some'}))[0]
    assert 'depth.colour_map' in ros_side.check(dict(defaults(), **{'depth.colour_map': 'rainbow'}))[0]
    assert 'type "ppm"' in ros_side.check(dict(defaults(), **{'science.channels': [
        'gas | Methane | /science/ch4 | ppm | ppm']}))[0]
    assert 'twice' in ros_side.check(dict(defaults(), **{'science.channels': [
        'a | A | /a | float32 | x', 'a | B | /b | float32 | y']}))[0]
    assert 'not "name, latitude, longitude"' in ros_side.check(dict(defaults(), **{'map.targets': ['Base 28.1']}))[0]
    assert 'not on the globe' in ros_side.check(dict(defaults(), **{'map.targets': ['Base, 128.1, 77.0']}))[0]
    assert ros_side.check(dict(defaults(), **{'map.targets': ['Drop, zone 1, 28.6139, 77.2090', '']})) == []


def test_what_a_browser_may_set_is_a_number_with_limits():
    for name in ros_side.BROWSER_SETTINGS:
        default, low, high, _ = ros_side.TABLE[name]
        assert isinstance(default, (int, float)) and low < high, name
        assert name not in ros_side.FIXED, name
    for name, (node_parameter, parameter, low, high, text) in ros_side.REMOTE.items():
        assert node_parameter in ros_side.TABLE and low < high and text, name
    assert 'mode' not in ros_side.BROWSER_SETTINGS       # the mode has its own request, and its own lock
    # what the TRAVERSAL page sets (VIDEO and RATE); the CAMERA page sets no rate
    assert {'drive_video.height', 'rate.drive_video'} <= set(ros_side.BROWSER_SETTINGS)
    assert not {'rate.d455_video', 'rate.cam3', 'rate.cam6', 'rate.cameras'} & set(ros_side.BROWSER_SETTINGS)


def test_every_stream_with_a_rate_exists_and_every_feed_has_a_stream():
    assert set(ros_side.RATES) <= set(protocol.STREAMS)
    assert set(ros_side.ON_DEMAND) <= set(protocol.SWITCHABLE)
    assert set(ros_side.ON_AT_START) <= set(protocol.SWITCHABLE)
    assert set(command_gate.MODES) == set(ros_side.MODE_OF.values())


def obstacle(x, y, nearest, source, kind=Obstacle.KIND_RAISED):
    return Obstacle(centroid=Point(x=x, y=y, z=0.3), extent=Vector3(x=0.4, y=0.2, z=0.6), min_range=nearest,
                    max_range=nearest + 0.4, bearing=math.atan2(y, x), width=0.2, source=source, kind=kind)


def test_obstacles_become_short_rows_and_the_nearest_is_named():
    message = ObstacleArray(obstacles=[obstacle(3.0, 0.5, 2.8, Obstacle.SOURCE_BOTH),
                                       obstacle(1.0, -1.0, 1.2, Obstacle.SOURCE_DEPTH, Obstacle.KIND_DROP)])
    rows = ros_side.obstacle_rows(message)
    assert rows[0] == [3.0, 0.5, 0.3, 0.4, 0.2, 0.6, 2.8, 9.5, 0.2, 3, 0]
    assert rows[1][6:] == [1.2, -45.0, 0.2, 2, 1]
    assert ros_side.closest(message) == {'range': 1.2, 'bearing': -45.0, 'source': 2, 'kind': 1}
    assert ros_side.closest(ObstacleArray()) is None and ros_side.obstacle_rows(ObstacleArray()) == []


def cloud(names, values, big_endian=False):
    values = np.asarray(values, dtype='<f4').reshape(-1, len(names))
    fields = [PointField(name=name, offset=4 * i, datatype=PointField.FLOAT32, count=1)
              for i, name in enumerate(names)]
    return PointCloud2(header=Header(frame_id='base_link'), height=1, width=len(values), fields=fields,
                       is_bigendian=big_endian, point_step=4 * len(names), row_step=4 * len(names) * len(values),
                       data=array.array('B', values.tobytes()), is_dense=True)


def test_x_and_y_are_read_from_a_point_cloud_whatever_else_it_carries():
    points = [[1.0, 2.0, 3.0, 7.0], [4.0, 5.0, 6.0, 8.0]]
    assert ros_side.cloud_xy(cloud(['x', 'y', 'z', 'cluster'], points)).tolist() == [[1.0, 2.0], [4.0, 5.0]]
    assert ros_side.cloud_xy(cloud(['z', 'y', 'x'], [[3.0, 2.0, 1.0]])).tolist() == [[1.0, 2.0]]
    assert ros_side.cloud_xy(cloud(['x', 'y', 'z'], np.zeros((0, 3)))).shape == (0, 2)
    assert ros_side.cloud_xy(cloud(['a', 'b'], [[1.0, 2.0]])).shape == (0, 2)           # no x and y: nothing
    assert ros_side.cloud_xy(cloud(['x', 'y'], [[1.0, 2.0]], big_endian=True)).shape == (0, 2)


def sighting(name, score, x, y, z, located=True):
    result = ObjectHypothesisWithPose()
    result.hypothesis.class_id, result.hypothesis.score = name, score
    detection = Detection3D(results=[result])
    detection.bbox.center.position.x, detection.bbox.center.position.y, detection.bbox.center.position.z = x, y, z
    if located:
        detection.bbox.size.x = detection.bbox.size.y = detection.bbox.size.z = 0.2
    return detection


def test_a_sighting_without_a_depth_has_a_bearing_but_no_range():
    message = Detection3DArray(header=Header(frame_id='camera_color_optical_frame'),
                               detections=[sighting('hammer', 0.8, -1.0, 0.0, 4.0),       # 1 m left, 4 m ahead
                                           sighting('wrench', 0.5, 0.7, 0.0, 0.7, located=False),
                                           Detection3D()])
    # no transform known: positions as they came, and no bearing is made up
    plain = ros_side.detections_3d(message)
    assert plain['frame'] == plain['reported_in'] == 'camera_color_optical_frame' and len(plain['rows']) == 2
    assert plain['rows'][0]['cls'] == 'hammer' and plain['rows'][0]['score'] == 0.8
    assert plain['rows'][0]['range'] == 4.12 and plain['rows'][0]['bearing'] is None
    assert (plain['rows'][0]['x'], plain['rows'][0]['z']) == (-1.0, 4.0) and plain['rows'][1]['range'] is None
    # the camera 0.2 m ahead of and 0.5 m above the rover's centre, looking straight ahead
    optical_to_body = np.array([[0.0, 0.0, 1.0], [-1.0, 0.0, 0.0], [0.0, -1.0, 0.0]])
    placed = ros_side.detections_3d(message, ('base_link', optical_to_body, np.array([0.2, 0.0, 0.5])))
    assert placed['frame'] == 'base_link' and placed['reported_in'] == 'camera_color_optical_frame'
    hammer, wrench = placed['rows']
    assert (hammer['x'], hammer['y'], hammer['z']) == (4.2, 1.0, 0.5)
    assert hammer['bearing'] == 13.4 and hammer['range'] == 4.12      # left is positive; distance from the camera
    assert wrench['range'] is None and wrench['bearing'] == -45.0       # a direction only: turned, not moved


def test_x_y_and_z_of_the_3d_map_are_read_whatever_else_it_carries():
    points = [[1.0, 2.0, 3.0, 9.0], [4.0, 5.0, 6.0, 9.0]]                # x, y, z and RTAB-Map's packed colour
    assert ros_side.cloud_xyz(cloud(['x', 'y', 'z', 'rgb'], points)).tolist() == [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]
    assert ros_side.cloud_xyz(cloud(['x', 'y'], [[1.0, 2.0]])).shape == (0, 3)            # no z: nothing
    assert ros_side.cloud_xyz(cloud(['x', 'y', 'z'], [[1.0, 2.0, 3.0]], big_endian=True)).shape == (0, 3)


def odometry(x, yaw, speed, variance=0.01):
    message = Odometry(header=Header(frame_id='odom'), child_frame_id='base_link')
    message.pose.pose.position.x = x
    message.pose.pose.orientation.z, message.pose.pose.orientation.w = math.sin(yaw / 2.0), math.cos(yaw / 2.0)
    message.pose.covariance[0] = variance
    message.twist.twist.linear.x, message.twist.twist.angular.z = speed, 0.5
    return message


def test_odometry_becomes_plain_values_and_rtabmaps_lost_odometry_is_seen():
    row = ros_side.odometry_row(odometry(2.5, math.radians(30.0), 0.4))
    assert row == {'frame': 'odom', 'child': 'base_link', 'x': 2.5, 'y': 0.0, 'z': 0.0, 'yaw': 30.0,
                   'speed': 0.4, 'turn': 28.6, 'lost': False}
    assert ros_side.odometry_row(odometry(0.0, 0.0, 0.0, variance=9999.0))['lost'] is True


def test_a_long_path_is_thinned_evenly_and_keeps_its_ends_and_its_length():
    message = Path(header=Header(frame_id='map'))
    for i in range(1001):                                                 # 10 m straight ahead, 1 cm apart
        pose = PoseStamped()
        pose.pose.position.x, pose.pose.position.y = i * 0.01, 1.0
        message.poses.append(pose)
    row = ros_side.path_row(message, 100)
    assert row['frame'] == 'map' and row['n'] == 1001 and row['length_m'] == 10.0
    assert len(row['points_cm']) == 200 and row['points_cm'][:2] == [0, 100] and row['points_cm'][-2:] == [1000, 100]
    assert ros_side.path_row(Path(), 100) == {'frame': '', 'n': 0, 'length_m': 0.0, 'points_cm': []}


class Publisher:
    def __init__(self, reliability, durability):
        self.qos_profile = QoSProfile(depth=1, reliability=reliability, durability=durability)


def test_a_map_kept_by_all_its_publishers_is_subscribed_to_so_that_it_arrives_at_once():
    kept = Publisher(ReliabilityPolicy.RELIABLE, DurabilityPolicy.TRANSIENT_LOCAL)
    assert ros_side.matching_qos([kept, kept]) is ros_side.KEPT
    assert ros_side.matching_qos([kept, Publisher(ReliabilityPolicy.RELIABLE, DurabilityPolicy.VOLATILE)]) \
        is ros_side.NEWEST
    assert ros_side.matching_qos([Publisher(ReliabilityPolicy.BEST_EFFORT, DurabilityPolicy.TRANSIENT_LOCAL)]) \
        is ros_side.NEWEST
    assert ros_side.matching_qos([]) is ros_side.NEWEST


def test_the_lidar_and_the_fusion_are_gone_from_the_backend():
    topics = [entry[1] for entry in ros_side.WATCHED.values()] + [entry[2] for entry in ros_side.ON_DEMAND.values()]
    assert '/scan' not in topics and not [t for t in topics if 'lidar' in t or 'fused' in t]
    assert 'lidar' not in ros_side.COMPONENT_NODES and 'fusion' not in ros_side.COMPONENT_NODES
    assert 'laser_frame' not in ros_side.TABLE and 'scan.bins' not in ros_side.TABLE
    assert set(ros_side.PERCEPTION) <= set(ros_side.COMPONENT_NODES)
    assert {'mapping', 'map_grid', 'global_costmap', 'map_cloud'} <= set(protocol.SWITCHABLE)


def test_the_rotation_of_a_quaternion():
    from geometry_msgs.msg import Quaternion
    half = math.sqrt(0.5)
    quarter_left = ros_side.turning(Quaternion(x=0.0, y=0.0, z=half, w=half))          # 90 degrees about z
    assert np.allclose(quarter_left @ np.array([1.0, 0.0, 0.0]), [0.0, 1.0, 0.0])
    optical = ros_side.turning(Quaternion(x=-0.5, y=0.5, z=-0.5, w=0.5))                # camera_link -> optical
    assert np.allclose(optical @ np.array([0.0, 0.0, 1.0]), [1.0, 0.0, 0.0])            # optical z is ahead
    assert np.allclose(optical @ np.array([1.0, 0.0, 0.0]), [0.0, -1.0, 0.0])           # optical x is right


def status(read_only=False, mode='RECON'):
    return {'mode': mode, 'mode_source': 'parameter', 'read_only': read_only,
            'settings': {'jpeg.quality': 50}, 'health': {'remote': {'detector.confidence': 0.35}},
            'link': {'budget_bps': 2e6, 'streams': {'terrain_grid': {'on': True}}}}


def test_the_check_tool_asks_only_for_what_is_already_so():
    hello = {'remote': {'detector.confidence': [0.05, 0.95, ''], 'detector.annotated_rate_hz': [0.5, 10.0, '']}}
    requests = dashboard_check.writes(hello, status())
    assert {'t': 'setting', 'name': 'jpeg.quality', 'value': 50} in requests
    assert {'t': 'mode', 'mode': 'RECON'} in requests
    assert {'t': 'streams', 'set': {'terrain_grid': True}} in requests
    assert {'t': 'parameter', 'name': 'detector.confidence', 'value': 0.35} in requests
    assert not [r for r in requests if r.get('name') == 'detector.annotated_rate_hz']   # its value is not known
    probed = set(protocol.REQUESTS) - {'ping'} - set(dashboard_check.NOT_PROBED)
    assert sorted({r['t'] for r in requests}) == sorted(probed)


def test_the_check_tool_judges_the_budget_and_the_lock():
    received = {'rgb': (2000000, 40), 'status': (50000, 20)}            # 10 s: 1.64 Mbit/s
    refused = {'ok': False, 'reason': 'read-only: the rover is in AUTONOMOUS mode'}
    asked = [({'t': 'setting', 'name': 'jpeg.quality', 'value': 50}, refused), ({'t': 'mode', 'mode': 'X'}, refused)]
    lines, passed = dashboard_check.judge(10.0, received, 2e6, [0.02, 0.04], asked, 'yes',
                                          status(read_only=True, mode='AUTONOMOUS'))
    assert passed and lines[1].startswith('rgb') and 'arrived 1640 kbit/s' in ' '.join(lines)
    assert not dashboard_check.judge(10.0, {'rgb': (4000000, 40)}, 2e6, [0.02], [], 'any', status())[1]
    assert not dashboard_check.judge(10.0, received, 2e6, [], [], 'any', status())[1]          # no ping answered
    taken = [({'t': 'setting', 'name': 'jpeg.quality', 'value': 50}, {'ok': True, 'reason': ''})]
    assert not dashboard_check.judge(10.0, received, 2e6, [0.02], taken, 'yes',
                                     status(read_only=True, mode='AUTONOMOUS'))[1]             # a write got through
    assert dashboard_check.judge(10.0, received, 2e6, [0.02], taken, 'no', status())[1]
    assert not dashboard_check.judge(10.0, received, 2e6, [0.02], [(taken[0][0], None)], 'no', status())[1]
    assert not dashboard_check.judge(10.0, received, 2e6, [0.02], [], 'yes', status())[1]      # not read-only


def test_the_check_tool_reads_the_frames_of_the_backend():
    names = {entry[0]: name for name, entry in protocol.STREAMS.items()}
    frame = dashboard_check.unpack(protocol.pack_json('status', 3, 1.0, {'mode': 'RECON'}), names)
    assert frame['stream'] == 'status' and frame['payload'] == {'mode': 'RECON'} and frame['sequence'] == 3
    grid = dashboard_check.unpack(protocol.pack('map_grid', 1, 1.0, {'w': 1}, b'\x01\x02'), names)
    assert grid['stream'] == 'map_grid' and grid['payload'] == b'\x01\x02'
    assert dashboard_check.HEADER.format == protocol.HEADER.format


def test_the_frontend_is_found_behind_the_links_of_a_symlink_install(tmp_path):
    from rover_dashboard import dashboard_node
    real, installed = tmp_path / 'src' / 'web', tmp_path / 'install' / 'web'
    (real / 'assets').mkdir(parents=True)
    (installed / 'assets').mkdir(parents=True)
    for name in ('index.html', 'assets/app.js'):
        (real / name).write_text('x')
        os.symlink(str(real / name), str(installed / name))
    assert dashboard_node.behind_links(str(installed)) == str(real)
    assert dashboard_node.behind_links(str(real)) == str(real)                 # copied files: as they are
    assert dashboard_node.behind_links(str(tmp_path / 'none')) == str(tmp_path / 'none')
